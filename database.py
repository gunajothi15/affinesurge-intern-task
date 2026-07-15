import hashlib
from sqlalchemy import create_engine, Column, String, Integer, Text, ForeignKey, inspect, text
from sqlalchemy.orm import declarative_base, sessionmaker

# 1. Setup the SQLite database file
DATABASE_URL = "sqlite:///medtech_manual.db"
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

# 2. The Node Table (Stores sections of the manual)
class Node(Base):
    __tablename__ = "nodes"
    
    id = Column(String, primary_key=True)         # Unique ID, e.g., "v1_section_1.1"
    logical_id = Column(String, index=True)       # Ties v1 and v2 sections together if they have the same title
    version = Column(String, nullable=False)      # "v1" or "v2"
    heading = Column(String, nullable=False)      # e.g., "1.1 Initial Setup"
    level = Column(Integer, nullable=False)        # Nesting level (1 for #, 2 for ##, etc.)
    body_text = Column(Text, default="")          # The actual text inside the section
    content_hash = Column(String, nullable=False) # A unique footprint of the text to see if it changed
    parent_id = Column(String, ForeignKey("nodes.id"), nullable=True)

# 3. The Selection Table (Stores groups of sections user wants to test)
class Selection(Base):
    __tablename__ = "selections"
    
    id = Column(String, primary_key=True)
    name = Column(String, nullable=False)
    version = Column(String, nullable=False)      # Which version this selection belongs to
    node_ids = Column(Text, nullable=False, default="[]")
    pinned_text = Column(Text, nullable=False, default="{}")

# 4. Helper function to initialize the database tables
def init_db():
    Base.metadata.create_all(bind=engine)

    inspector = inspect(engine)
    if "selections" in inspector.get_table_names():
        existing_columns = {column["name"] for column in inspector.get_columns("selections")}
        if "node_ids" not in existing_columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE selections ADD COLUMN node_ids TEXT NOT NULL DEFAULT '[]'"))
        if "pinned_text" not in existing_columns:
            with engine.begin() as conn:
                conn.execute(text("ALTER TABLE selections ADD COLUMN pinned_text TEXT NOT NULL DEFAULT '{}'"))