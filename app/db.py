import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone

DB_PATH = os.environ.get("PANTRY_DB", os.path.join(os.path.dirname(__file__), "..", "data", "pantry.db"))

SCHEMA = """
create table if not exists ingredients (
  id text primary key,
  owner text not null,
  name text not null,
  brand text,
  barcodes text not null default '[]',
  serving_label text,
  serving_size real,
  basis_unit text not null default 'g',
  nutrients text not null,
  source text not null default 'manual',
  status text not null default 'draft',
  created_at text not null,
  updated_at text not null
);
create index if not exists ingredients_owner_idx on ingredients(owner);
"""


def connect():
    os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA)
    return c


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id():
    return str(uuid.uuid4())


def row_to_dict(r):
    d = dict(r)
    d["barcodes"] = json.loads(d["barcodes"])
    d["nutrients"] = json.loads(d["nutrients"])
    return d
