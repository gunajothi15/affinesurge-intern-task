import hashlib
import os
import re

import pdfplumber

from database import Node, SessionLocal, init_db

# This regex matches patterns like: "1.", "1.1", "2.1.1.1", "12.3.4"
HEADING_REGEX = re.compile(r'^(\d+(?:\.\d+)*)\.?\s+(.*)$')


def calculate_hash(text: str) -> str:
    """Creates a unique digital fingerprint of the text to spot changes later."""
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()


def get_heading_level(section_number: str) -> int:
    """Determines nesting depth: '1' is level 1, '1.1' is level 2, '2.1.1.1' is level 4."""
    return len(section_number.split("."))


def build_node_id(version: str, section_number: str, occurrence_counts: dict) -> str:
    """Generate a strictly unique primary key while keeping logical_id clean."""
    key = (version, section_number)
    occurrence_counts[key] = occurrence_counts.get(key, 0) + 1
    count = occurrence_counts[key]

    if count == 1:
        return f"{version}_section_{section_number}"
    return f"{version}_section_{section_number}_occ{count}"


def parse_pdf_to_db(pdf_path: str, version: str):
    """Parses the PDF manual and saves its structured tree to the database."""
    session = SessionLocal()
    init_db()

    current_node = None
    node_list = []
    occurrence_counts = {}
    seen_ids = set()

    try:
        with pdfplumber.open(pdf_path) as pdf:
            for page in pdf.pages:
                text = page.extract_text()
                if not text:
                    continue

                for raw_line in text.splitlines():
                    line = raw_line.strip()
                    if not line:
                        continue

                    match = HEADING_REGEX.match(line)
                    if match:
                        if current_node:
                            current_node["content_hash"] = calculate_hash(current_node["body_text"])
                            node_list.append(current_node)

                        section_num = match.group(1)
                        heading_title = match.group(2)
                        level = get_heading_level(section_num)

                        logical_id = f"section_{section_num}"
                        node_id = build_node_id(version, section_num, occurrence_counts)

                        current_node = {
                            "id": node_id,
                            "logical_id": logical_id,
                            "version": version,
                            "heading": f"{section_num} {heading_title}",
                            "level": level,
                            "body_text": "",
                            "parent_id": None,
                            "content_hash": "",
                        }
                    else:
                        if current_node:
                            if current_node["body_text"]:
                                current_node["body_text"] += "\n" + line
                            else:
                                current_node["body_text"] = line

            if current_node:
                current_node["content_hash"] = calculate_hash(current_node["body_text"])
                node_list.append(current_node)

        stack = []
        for node_dict in node_list:
            level = node_dict["level"]

            while stack and stack[-1]["level"] >= level:
                stack.pop()

            if stack:
                node_dict["parent_id"] = stack[-1]["id"]

            stack.append(node_dict)

            if node_dict["id"] in seen_ids:
                continue

            seen_ids.add(node_dict["id"])
            db_node = Node(
                id=node_dict["id"],
                logical_id=node_dict["logical_id"],
                version=node_dict["version"],
                heading=node_dict["heading"],
                level=node_dict["level"],
                body_text=node_dict["body_text"],
                content_hash=node_dict["content_hash"],
                parent_id=node_dict["parent_id"],
            )
            session.merge(db_node)

        session.commit()
        print(f"Successfully parsed and saved {len(node_list)} nodes for version '{version}'!")
    finally:
        session.close()


if __name__ == "__main__":
    files_to_parse = []
    if os.path.exists("ct200_manual.pdf"):
        files_to_parse.append(("ct200_manual.pdf", "v1"))
    if os.path.exists("ct200_manual_v2.pdf"):
        files_to_parse.append(("ct200_manual_v2.pdf", "v2"))

    if not files_to_parse:
        print("Please place 'ct200_manual.pdf' and 'ct200_manual_v2.pdf' in this folder to test!")
    else:
        for pdf_path, version in files_to_parse:
            parse_pdf_to_db(pdf_path, version)
