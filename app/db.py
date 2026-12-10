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
create table if not exists recipes (
  id text primary key, owner text not null, name text not null, servings real not null default 1,
  cooked_weight_g real, notes text, source text, on_id text, created_at text, updated_at text);
create table if not exists recipe_items (
  id text primary key, recipe_id text not null references recipes(id) on delete cascade, position integer not null,
  text text, ingredient_id text, general json, amount real, unit text);
create table if not exists ingredient_map (
  owner text not null, key text not null, ingredient_id text not null, primary key (owner, key));
create index if not exists recipe_items_recipe_idx on recipe_items(recipe_id);
create index if not exists ingredients_owner_idx on ingredients(owner);
create table if not exists users (
  id text primary key,
  username text not null unique,
  email text,
  display_name text,
  role text not null default 'user',
  password_hash text,
  oidc_sub text unique,
  disabled integer not null default 0,
  created_at text not null
);
"""


def connect():
    os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA)
    _migrate_sync(c)
    return c


def _migrate_sync(c):
    """Columns the Mealie sync needs on older databases."""
    have = {r[1] for r in c.execute("pragma table_info(recipes)")}
    with c:
        for col in ("mealie_slug", "mealie_updated", "mealie_hash", "pushed_hash", "sync_state", "sync_note", "synced_at", "on_hash", "mealie_id", "mealie_image"):
            if col not in have:
                c.execute(f"alter table recipes add column {col} text")
    icols = {r[1] for r in c.execute("pragma table_info(recipe_items)")}
    with c:
        if "key" not in icols:
            c.execute("alter table recipe_items add column key text")
        if "skip" not in icols:
            c.execute("alter table recipe_items add column skip integer not null default 0")
        if "entered_qty" not in icols:
            c.execute("alter table recipe_items add column entered_qty real")
        if "entered_unit" not in icols:
            c.execute("alter table recipe_items add column entered_unit text")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id():
    return str(uuid.uuid4())


def row_to_dict(r):
    d = dict(r)
    d["barcodes"] = json.loads(d["barcodes"])
    d["nutrients"] = json.loads(d["nutrients"])
    return d
