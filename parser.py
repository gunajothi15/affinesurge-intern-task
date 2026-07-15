import re
import hashlib
import pdfplumber
from sqlalchemy.orm import Session
from database import Node, SessionLocal, init_db

# This regex matches patterns like: "1.", "1.1", "2.1.1.1", "12.3.4"
HEADING_REGEX = re.compile(r'^(\d+(?:\.\d+)*)\.?\s+(.*)$')

def calculate_hash(text: str) -> str:
    """Creates a unique digital fingerprint of the text to spot changes later."""
    return hashlib.sha256(text.strip().encode('utf-8')).hexdigest()

def get_heading_level(section_number: str) -> int:
    """Determines nesting depth: '1' is level 1, '1.1' is level 2, '2.1.1.1' is level 4."""
    return len(section_number.split('.'))

def parse_pdf_to_db(pdf_path: str, version: str):
    """Parses the PDF manual and saves its structured tree to the database."""
    session = SessionLocal()
    init_db()  # Make sure our tables are ready!
    
    current_node = None
    node_list = []
    
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            text = page.extract_text()
            if not text:
                continue
                
            lines = text.split('\n')
            for line in lines:
                line = line.strip()
                if not line:
                    continue
                
                # Check if this line is a section heading
                match = HEADING_REGEX.match(line)
                if match:
                    # If we have an active node, save it before starting a new one
                    if current_node:
                        current_node['content_hash'] = calculate_hash(current_node['body_text'])
                        node_list.append(current_node)
                    
                    section_num = match.group(1)
                    heading_title = match.group(2)
                    level = get_heading_level(section_num)
                    
                    # Generate a clean, unique logical ID based on the title & section
                    logical_id = f"section_{section_num}"
                    
                    # Create the dictionary for our database node
                    current_node = {
                        "id": f"{version}_{logical_id}",
                        "logical_id": logical_id,
                        "version": version,
                        "heading": f"{section_num} {heading_title}",
                        "level": level,
                        "body_text": "",
                        "parent_id": None
                    }
                else:
                    # It's body text! Append it to our active section
                    if current_node:
                        if current_node['body_text']:
                            current_node['body_text'] += "\n" + line
                        else:
                            current_node['body_text'] = line
            
        # Append the final remaining node
        if current_node:
            current_node['content_hash'] = calculate_hash(current_node['body_text'])
            node_list.append(current_node)

    # Determine parent-child hierarchy based on nesting levels
    # (A simple stack helps us find the closest parent of a higher level)
    stack = []
    for node_dict in node_list:
        level = node_dict['level']
        
        # Pop from stack until we find a node with a lower level (the parent)
        while stack and stack[-1]['level'] >= level:
            stack.pop()
            
        if stack:
            node_dict['parent_id'] = stack[-1]['id']
            
        stack.append(node_dict)
        
        # Write/Update the SQLite Database
        db_node = Node(
            id=node_dict['id'],
            logical_id=node_dict['logical_id'],
            version=node_dict['version'],
            heading=node_dict['heading'],
            level=node_dict['level'],
            body_text=node_dict['body_text'],
            content_hash=node_dict['content_hash'],
            parent_id=node_dict['parent_id']
        )
        session.merge(db_node) # Merge handles overwriting if we re-run ingestion!
        
    session.commit()
    session.close()
    print(f"Successfully parsed and saved {len(node_list)} nodes for version '{version}'!")

if __name__ == "__main__":
    # Feel free to run this directly to test parsing v1!
    # Make sure you place 'ct200_manual.pdf' in your workspace directory
    import sys
    import os
    if os.path.exists("ct200_manual.pdf"):
        parse_pdf_to_db("ct200_manual.pdf", "v1")
    else:
        print("Please place 'ct200_manual.pdf' in this folder to test!")